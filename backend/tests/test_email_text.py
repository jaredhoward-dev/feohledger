"""Names in the platform's own emails are one line, with no markup and no
link (decisions §703, fraud review F8), in every email the owner model sends."""

from __future__ import annotations

from datetime import UTC, datetime

from app.services.email_text import (
    MAX_NAME_LENGTH,
    address_for_email,
    name_for_email,
    name_on_one_line,
)

HOSTILE = "Acme\r\nBcc: x@evil.test <a href='https://evil.test/login'>Pay</a> www.evil.test"


def _clean(text: str) -> None:
    assert "\n" not in text and "\r" not in text
    assert "<" not in text and ">" not in text
    assert "https://" not in text and "www." not in text
    assert "evil.test" not in text


def test_name_for_email_strips_lines_markup_and_links():
    out = name_for_email(HOSTILE)
    _clean(out)
    assert out.startswith("Acme Bcc:")
    assert "evil[.]test" in out
    assert name_for_email("Smith & Co.") == "Smith & Co."
    assert name_for_email("‮evil​") == "evil"
    assert name_for_email("   ", fallback="there") == "there"
    long = name_for_email("x" * 200)
    assert len(long) == MAX_NAME_LENGTH and long.endswith("…")
    assert address_for_email("pat@example.test\r\n<b>") == "pat@example.testb"


def test_dot_lookalikes_and_internationalised_domains_are_defanged():
    """Fraud round-4 N6 (§703): a "dot" is any character a mail client reads
    as one, and a domain is any script's."""
    for dot in ("\u3002", "\uff0e", "\uff61", "\u2024", "\ufe52"):
        out = name_for_email(f"Pay at evil{dot}test now")
        assert "evil[.]test" in out, repr(dot)
        assert dot not in out
    assert name_for_email("bücher.example") == "bücher[.]example"
    assert name_for_email("xn--bcher-kva.xn--p1ai") == "xn--bcher-kva[.]xn--p1ai"
    assert name_for_email("пример.рф") == "пример[.]рф"
    assert name_for_email("例え。テスト") == "例え[.]テスト"
    # A sentence's full stop, an initial and a decimal are not domains.
    assert name_for_email("Smith & Co. Ltd") == "Smith & Co. Ltd"
    assert name_for_email("Version 2.5") == "Version 2.5"


def test_the_invite_the_partner_notices_and_the_claim_notice_filter_their_names():
    from app.services import owner_claims, partner_link_notices

    when = datetime(2026, 12, 8, tzinfo=UTC)
    for message in (
        partner_link_notices.owner_named_partner_email(
            to="p@example.test",
            full_name=HOSTILE,
            actor_name=HOSTILE,
            actor_email="a@example.test\r\nX",
            child_name=HOSTILE,
            owner_email="o@example.test\r\n<b>",
        ),
        owner_claims.claim_started_partner_email(
            to="p@example.test",
            full_name=HOSTILE,
            org_name=HOSTILE,
            claimant_name=HOSTILE,
            claimant_email="c@example.test\r\nX",
            completes_at=when,
        ),
    ):
        _assert_email_clean(message)


def _assert_email_clean(message) -> None:
    _clean(message.subject)
    first_line = message.body_text.split("\n", 1)[0]
    _clean(first_line)
    assert "evil.test/login" not in message.body_text
    assert "<a href" not in message.body_text


def test_name_on_one_line_keeps_visible_text_and_nothing_else():
    """The filter for a name printed as plain text on a screen: one bounded
    line, no control or direction characters. Dots and brackets stay."""
    assert name_on_one_line("Acme\r\n\u202eLedger\u200b  Co.") == "Acme Ledger Co."
    assert name_on_one_line("acme.example <EU>") == "acme.example <EU>"
    long_name = name_on_one_line("L" * 300)
    assert len(long_name) == MAX_NAME_LENGTH and long_name.endswith("…")
    assert name_on_one_line("\u200b\n", fallback="-") == "-"
    assert name_on_one_line(None) == ""


def test_every_owner_model_email_runs_its_names_through_the_filter():
    from app.api.set_password_links import workspace_admin_email
    from app.api.workspace_lookup import workspace_address_message
    from app.services import owner_claims, partner_staff, workspace_owner
    from app.services.membership_invitations import invitation_email

    when = datetime(2026, 12, 8, tzinfo=UTC)
    messages = [
        workspace_owner.recovery_email(
            to="o@example.test", full_name=HOSTILE, org_name=HOSTILE, link="https://app.test/x"
        ),
        workspace_owner.admin_recovered_email(
            to="o@example.test",
            full_name=HOSTILE,
            org_name=HOSTILE,
            owner_name=HOSTILE,
            for_partner=True,
        ),
        owner_claims.claim_notice_email(
            to="o@example.test",
            full_name=HOSTILE,
            org_name=HOSTILE,
            claimant_name=HOSTILE,
            claimant_email="c@example.test\r\nX",
            completes_at=when,
            link="https://app.test/x",
        ),
        owner_claims.claim_completed_email(
            to="o@example.test",
            full_name=HOSTILE,
            org_name=HOSTILE,
            claimant_name=HOSTILE,
            for_partner=False,
        ),
        partner_staff.no_admin_email(
            to="o@example.test",
            full_name=HOSTILE,
            child_name=HOSTILE,
            partner_name=HOSTILE,
            audience=partner_staff.NOTICE_OWNER,
        ),
        invitation_email(
            to="o@example.test",
            full_name=HOSTILE,
            org_name=HOSTILE,
            link="https://app.test/x",
            expires_hours=72,
            new_workspace_sign_in=None,
        ),
        workspace_admin_email(
            org_name=HOSTILE,
            admin_name=HOSTILE,
            admin_email="o@example.test",
            link="https://a.test/x",
        ),
        workspace_address_message(
            to="o@example.test",
            full_name=HOSTILE,
            workspaces=[(HOSTILE, "https://a.test/login")],
            locale="en",
        ),
        workspace_address_message(
            to="o@example.test",
            full_name=HOSTILE,
            workspaces=[(HOSTILE, "https://a.test/login"), (HOSTILE, "https://b.test/login")],
            locale="en",
        ),
    ]
    for message in messages:
        _assert_email_clean(message)
