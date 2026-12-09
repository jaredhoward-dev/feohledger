"""Public mail providers: domains anyone can sign up at (decisions §709).

An address on one of these says nothing about who runs a business, so:

* an ownership claim is backed by domain proof only when the owner signs in
  with an address on a company domain (``services/owner_claims``): proving
  control of ``gmail.com`` is not possible, and would mean nothing;
* the invoice fraud rule flags a vendor whose email is on one
  (``services/invoice_warnings``'s ``personal_email_domains`` default, which
  an organization can still extend in its own settings).

Lowercase registrable domains. Not exhaustive: a provider missing here reads
as a company domain, where the TXT proof still cannot be produced by anyone
but whoever controls that domain's DNS.
"""

PUBLIC_MAIL_DOMAINS: frozenset[str] = frozenset(
    {
        "aol.com",
        "fastmail.com",
        "gmail.com",
        "gmx.com",
        "gmx.de",
        "gmx.net",
        "googlemail.com",
        "hey.com",
        "hotmail.co.uk",
        "hotmail.com",
        "hotmail.fr",
        "icloud.com",
        "live.com",
        "mac.com",
        "mail.com",
        "mail.ru",
        "me.com",
        "msn.com",
        "naver.com",
        "outlook.com",
        "proton.me",
        "protonmail.com",
        "qq.com",
        "t-online.de",
        "tutanota.com",
        "web.de",
        "yahoo.co.jp",
        "yahoo.co.uk",
        "yahoo.com",
        "yahoo.fr",
        "yandex.com",
        "yandex.ru",
        "zoho.com",
        "163.com",
        "126.com",
    }
)


def email_domain(email: str | None) -> str | None:
    """The lowercase domain of ``email``, or None when it has none."""
    if not email or "@" not in email:
        return None
    domain = email.rsplit("@", 1)[1].strip().lower().rstrip(".")
    return domain or None


def is_public_mail_domain(domain: str | None) -> bool:
    """Whether ``domain`` (or a subdomain of one) is a public mail provider."""
    if not domain:
        return True
    domain = domain.lower().rstrip(".")
    return any(domain == d or domain.endswith("." + d) for d in PUBLIC_MAIL_DOMAINS)
