"""Names in the platform's own emails (#614 Phase 3, decisions §703).

A workspace name, a partner's name and a person's name are typed by
whoever created them, and the owner-model emails put them in front of
other people: an invitation, the no-admin notice, owner recovery, an
ownership claim, a handover. Sent from FeohLedger's own address, a name
carrying a sentence, a link or a forged second line would read as ours.

:func:`name_for_email` is the one filter every such builder runs its names
through: no line breaks or other control and format characters (so no
header or line injection in a subject), no markup brackets, no links (a
scheme or ``www.`` address is dropped, a bare domain is defanged so no mail
client makes it a link), whitespace collapsed, and a bounded length. A
"dot" is any character a mail client or browser reads as a label separator
(the ideographic and fullwidth full stops among them), and a domain is any
script's: an internationalised name, or its ``xn--`` form, is defanged like
an ASCII one.

What :func:`name_for_email` returns is an :class:`EmailName`, and a builder
that takes a name from its caller passes it through :func:`as_email_name`, so
no builder can print a name that skipped the filter (decisions §809). A
reader outside the workspace also gets its address beside its name
(:func:`workspace_label_for_email`).

:func:`free_text_for_email` is the filter for a sentence someone typed that
such an email quotes: the words stay, the links stop being links.

:func:`name_on_one_line` is the lighter filter for a name shown as plain text
on one of the app's own screens before the reader is inside the workspace
(the list a sign-in on the wrong page answers with): one line, no control or
format characters, a bounded length. It leaves dots and brackets alone,
since the screen prints text and makes nothing a link.
"""

from __future__ import annotations

import re
import unicodedata

#: A name longer than this is cut, with an ellipsis.
MAX_NAME_LENGTH = 80


class EmailName(str):
    """A name that has been through :func:`name_for_email`.

    Only :func:`name_for_email` makes one, so holding an ``EmailName`` is the
    proof a builder needs that the text is one line, carries no markup and no
    link. A builder that takes a name from a caller passes it through
    :func:`as_email_name`, which filters anything that is not already one, so
    no builder can interpolate an unfiltered name whatever its caller hands it
    (decisions §809).
    """

    __slots__ = ()


def as_email_name(value: object, *, fallback: str = "") -> EmailName:
    """``value`` as an :class:`EmailName`: unchanged if it already is one,
    otherwise filtered by :func:`name_for_email`."""
    if isinstance(value, EmailName) and value:
        return value
    return name_for_email(value, fallback=fallback)


def org_name_for_email(org: object, *, fallback: str = "your customer") -> EmailName:
    """The name a workspace goes by in mail, filtered: ``organizations.name``,
    the one name every surface shows. A ``settings.company.name`` stored
    before §811 is never read (decisions §811)."""
    return name_for_email(getattr(org, "name", ""), fallback=fallback)


def workspace_label_for_email(name: object, base_url: str | None) -> EmailName:
    """A workspace's name with its address beside it, for a reader outside
    the workspace (a supplier, someone looking up their sign-in page): the
    address is the part nobody but FeohLedger chose, so it says which
    workspace this is whatever the name claims. ``Acme (acme.example.com)``."""
    label = as_email_name(name)
    host = _host_of(base_url)
    if not host:
        return label
    return EmailName(f"{label} ({host})" if label else host)


def _host_of(base_url: str | None) -> str:
    from urllib.parse import urlsplit

    if not base_url:
        return ""
    try:
        host = urlsplit(base_url).hostname or ""
    except ValueError:
        return ""
    # A host is ASCII letters, digits, dots and hyphens; anything else is not
    # printed.
    return host if re.fullmatch(r"[a-z0-9.-]{1,253}", host) else ""


# No word boundary before a scheme or after a domain: kana and kanji are word
# characters too, so a link with Japanese run straight on has none, and a mail
# client links it all the same.
_SCHEME_URL = re.compile(r"(?i)[a-z][a-z0-9+.-]{0,31}://\S*")
_WWW = re.compile(r"(?i)\bwww\.\S*")
# Characters that read as a domain's dot (UTS #46 label separators, and the
# look-alikes NFKC does not already fold to "."): each becomes ".".
_DOT_LOOKALIKES = str.maketrans(dict.fromkeys("\u3002\uff0e\uff61\u2024\ufe52\u0701\u0702", "."))
# A domain's dot (`example.com`, `pay.example.co.uk`, `bücher.example`,
# `xn--bcher-kva.xn--p1ai`): between a letter, digit or hyphen of any script
# and two letters or a punycode label. What follows those is not asked, so
# `evil.com_` and `evil.comをご確認` are caught; defanging too much only prints a
# bracketed dot.
_DOMAIN_DOT = re.compile(r"(?i)(?<=[\w-])\.(?=xn--|[^\W\d_]{2})")
_MARKUP = re.compile(r"[<>]")
_SPACE = re.compile(r"\s+")


def _printable(text: str) -> str:
    # Cc (controls, CR/LF/TAB), Cf (bidi overrides, zero-width), Zl/Zp
    # (line / paragraph separators): each becomes a space.
    return "".join(
        " " if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") else ch for ch in text
    )


def name_for_email(
    value: object, *, fallback: str = "", max_length: int = MAX_NAME_LENGTH
) -> EmailName:
    """``value`` made safe to print in an email body or subject: one line,
    no markup, no link. ``fallback`` when nothing is left."""
    if isinstance(value, EmailName) and value and len(value) <= max_length:
        return value
    text = unicodedata.normalize("NFKC", str(value or ""))
    # Brackets first: removed last, they would join what the filters below read
    # as two words.
    text = _MARKUP.sub("", _printable(text)).translate(_DOT_LOOKALIKES)
    text = _SCHEME_URL.sub(" ", text)
    text = _WWW.sub(" ", text)
    text = _DOMAIN_DOT.sub("[.]", text)
    return EmailName(_one_bounded_line(text, max_length) or fallback)


# A dot look-alike between Latin labels (`evil。com`). Elsewhere it is the full
# stop that ends a Japanese sentence, and stays one.
_LATIN_LOOKALIKE_DOMAIN = re.compile(
    r"(?i)([a-z0-9\u00c0-\u024f-])[\u3002\uff0e\uff61\u2024\ufe52\u0701\u0702]"
    r"(?=xn--|[a-z]{2})"
)


_FULLWIDTH = re.compile(r"[\uff10-\uff19\uff21-\uff3a\uff41-\uff5a]")


def free_text_for_email(value: object, *, max_length: int) -> str:
    """A sentence or two someone typed, quoted in mail the platform sends in
    their stead (the reason for an extension, decisions §874): one bounded
    line, no control or format characters, no markup brackets, and no link a
    mail client could make clickable.

    Unlike :func:`name_for_email` it drops no words: the reader is owed the
    text, so an address in it stays readable, only defanged
    (``https[://]pay[.]example``). A caller still escapes it for HTML."""
    # Brackets first: removed last, they would join `evil.<com` into a domain.
    text = _MARKUP.sub("", _printable(str(value or "")))
    # Full-width Latin letters and digits read as the plain ones, and a link
    # made of them can work: folded one by one, so no other character changes.
    text = _FULLWIDTH.sub(lambda m: unicodedata.normalize("NFKC", m.group(0)), text)
    text = _LATIN_LOOKALIKE_DOMAIN.sub(r"\1.", text)
    text = _DOMAIN_DOT.sub("[.]", text)
    text = text.replace("://", "[://]")
    return _one_bounded_line(text, max_length)


def name_on_one_line(
    value: object, *, fallback: str = "", max_length: int = MAX_NAME_LENGTH
) -> str:
    """``value`` as one bounded line of visible text: control and format
    characters (line breaks, bidi overrides, zero-width) become spaces,
    whitespace is collapsed, and a long name is cut with an ellipsis."""
    return _one_bounded_line(_printable(str(value or "")), max_length) or fallback


def _one_bounded_line(text: str, max_length: int) -> str:
    text = _SPACE.sub(" ", text).strip()
    if len(text) > max_length:
        text = text[: max_length - 1].rstrip() + "…"
    return text


def address_for_email(value: object) -> str:
    """An email address shown in an email's text: one line, no markup. Its
    own dots stay (it names the person), but nothing else rides along."""
    text = _printable(unicodedata.normalize("NFKC", str(value or "")))
    text = _MARKUP.sub("", text)
    return _SPACE.sub("", text)[:320]
