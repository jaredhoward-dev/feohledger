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
an ASCII one, and so is a bare IPv4 address.

What :func:`name_for_email` returns is an :class:`EmailName`, and a builder
that takes a name from its caller passes it through :func:`as_email_name`, so
no builder can print a name that skipped the filter (decisions §809). A
reader outside the workspace also gets its address beside its name
(:func:`workspace_label_for_email`).

:func:`free_text_for_email` is the filter for a sentence someone typed that
such an email quotes: the words stay, the links stop being links. The two
differ in one thing. A name has no sentences, so every dot look-alike in it is
read as a dot; in a sentence ``。`` is a full stop, so it is a domain's dot only
when a real top-level domain follows (IANA's list, ``app.utils.top_level_domains``),
between Latin letters, or after ``www``.

:func:`reference_for_email` (an invoice or contract number) and
:func:`vendor_name_for_email` only defang: people match on both, so no part is
dropped or cut. :func:`product_name_for_email` does the same for a white-label
brand; mail reads it through ``branding.brand_name_in_mail`` (decisions §937).
:func:`lines_for_email` is the filter for a whole body someone wrote (decisions
§882). :func:`name_has_link` asks the same question before a name is stored.

Both defang (decisions §881): a domain in any script, with a port, a path,
userinfo or an unspaced script's text around it, and four numbers of 0 to 255
joined by dots. A version string of that shape (``10.0.0.1``) is defanged too,
since a mail client cannot tell. Left alone: ``。`` before a Chinese, Japanese or
Korean top-level domain with more of the sentence run on (``。みんなで``), an
IPv6 address with no scheme (with one, its ``://`` is defanged), an IPv4 address
in short, hexadecimal or single-number form (``127.1``), ``mailto:`` to a name
without a dot, and phone numbers.

:func:`name_on_one_line` is the lighter filter for a name shown as plain text
on one of the app's own screens before the reader is inside the workspace
(the list a sign-in on the wrong page answers with): one line, no control or
format characters, a bounded length. It leaves dots and brackets alone,
since the screen prints text and makes nothing a link.
"""

from __future__ import annotations

import re
import unicodedata

from app.utils.top_level_domains import top_level_domains

#: A name longer than this is cut, with an ellipsis.
MAX_NAME_LENGTH = 80

#: Room for the longest invoice or contract number a column holds (100
#: characters) with every dot bracketed, so a reference is not cut.
MAX_REFERENCE_LENGTH = 400

#: The same for the longest supplier name (255 characters).
MAX_VENDOR_NAME_LENGTH = 1020

#: Room for the longest reason someone may type (2,000 characters) with its
#: links defanged: the reader is owed all of it.
MAX_REASON_LENGTH = 8000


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
_LOOKALIKES = "\u3002\uff0e\uff61\u2024\ufe52\u0701\u0702"
_DOT_LOOKALIKES = str.maketrans(dict.fromkeys(_LOOKALIKES, "."))
_ANY_DOT = re.compile(f"[.{_LOOKALIKES}]")
# Numbers joined by dots. Possessive, and started only where a number starts,
# so a long run is read once.
_DOTTED_NUMBERS = re.compile(
    f"(?<![0-9])[0-9]++(?:[.{_LOOKALIKES}][0-9]++){{3,}}+",
)
_SCHEME_MARK = re.compile(r"\[://\]|://")
# Scripts written without spaces between words (Han, kana, and Hangul, whose
# particles join the word): the end of a word is not marked in them.
_UNSPACED = re.compile(
    "[\u3005-\u3007\u3040-\u30ff\u3400-\u9fff\uac00-\ud7af\uf900-\ufaff\U00020000-\U0003ffff]"
)
_ASCII_LABEL = re.compile(r"[a-z0-9-]+")
# Longer than any top-level domain (24 characters today).
_TLD_WINDOW = 64
_MARKUP = re.compile(r"[<>]")
_SPACE = re.compile(r"\s+")


def _printable(text: str) -> str:
    # Cc (controls, CR/LF/TAB), Cf (bidi overrides, zero-width), Zl/Zp
    # (line / paragraph separators): each becomes a space.
    return "".join(
        " " if unicodedata.category(ch) in ("Cc", "Cf", "Zl", "Zp") else ch for ch in text
    )


def _is_label_char(ch: str) -> bool:
    """Whether ``ch`` can belong to a domain's label as a mail client reads
    one: a letter, digit, hyphen or underscore, a combining mark (the vowel
    signs of Hindi or Tamil, which ``\\w`` leaves out), or a symbol (`❤`, and
    the skin tone that can follow one)."""
    category = unicodedata.category(ch)
    return ch == "-" or category[0] in "LMN" or category in ("Pc", "So") or "🏻" <= ch <= "🏿"


def _starts_with_tld(after: str) -> bool:
    """Whether ``after`` (folded text that follows a dot) begins with a label
    that is a top-level domain."""
    known = top_level_domains()
    if ascii_label := _ASCII_LABEL.match(after):
        # Where plain letters stop the domain stops: `例え。jpをご確認`.
        label = ascii_label.group(0)
        return label in known or label.startswith("xn--")
    end = 0
    while end < len(after) and _is_label_char(after[end]):
        end += 1
    label = after[:end]
    if label in known:
        return True
    # A spaced script's domain also stops where an unspaced one begins
    # (`правда。рфをご確認`). An unspaced one with more text run on
    # (`。みんなで`, `。中国的`) is how a sentence starts, and stays one.
    unspaced = _UNSPACED.search(label)
    return bool(unspaced and unspaced.start()) and label[: unspaced.start()] in known


def _dot_makes_a_domain(text: str, at: int) -> bool:
    if at == 0 or not _is_label_char(text[at - 1]):
        return False
    after = unicodedata.normalize("NFKC", text[at + 1 : at + 1 + _TLD_WINDOW]).casefold()
    if not after or not _is_label_char(after[0]):
        return False
    if text[max(0, at - 3) : at].lower() == "www":
        return True
    two_letters = len(after) > 1 and all(unicodedata.category(ch)[0] in "LM" for ch in after[:2])
    if text[at] == ".":
        # Two letters are enough, known domain or not: a full stop is
        # followed by a space, and defanging too much only prints a bracket.
        return two_letters or after.startswith("xn--")
    # A look-alike is also the full stop that ends a Japanese or Chinese
    # sentence, with the next one run straight on. Between plain Latin letters
    # it is not that; elsewhere what follows must be a real domain.
    if re.match(r"[A-Za-z0-9\u00c0-\u024f-]", text[at - 1]) and re.match(r"[a-z]{2}", after):
        return True
    return _starts_with_tld(after)


def _ip_dots(text: str) -> set[int]:
    """Where the dots of an IPv4 address are: four numbers of 0 to 255 in a
    row. A version string of that shape is one too, since a mail client cannot
    tell; three numbers (a date, `1.2.3`) or a group over 255 are not."""
    dots: set[int] = set()
    for run in _DOTTED_NUMBERS.finditer(text):
        in_a_row = 0
        for number in re.finditer(r"[0-9]+", run.group(0)):
            digits = number.group(0)
            in_a_row = in_a_row + 1 if len(digits) <= 3 and int(digits) <= 255 else 0
            if in_a_row == 4:
                dots.update(run.start() + dot.start() for dot in _ANY_DOT.finditer(run.group(0)))
                break
    return dots


def _defang(text: str) -> str:
    """``text`` with ``[.]`` for every dot that would make a domain or an IPv4
    address, and ``[://]`` for every ``://``. Defanged text is unchanged. Styled
    letters and digits are read as the plain ones but printed as they are."""
    read = _unstyled(text)  # one character for one, so positions agree
    ip_dots = _ip_dots(read)
    text = _ANY_DOT.sub(
        lambda m: (
            "[.]" if m.start() in ip_dots or _dot_makes_a_domain(read, m.start()) else m.group(0)
        ),
        text,
    )
    return _SCHEME_MARK.sub("[://]", text)


def _defanged_line(text: str, max_length: int) -> str:
    """:func:`_defang` and the length cut, repeated until neither changes the
    text: a cut can end a word early and so make it a domain."""
    text = _one_bounded_line(_defang(text), max_length)
    while (again := _one_bounded_line(_defang(text), max_length)) != text:
        text = again
    return text


def name_for_email(
    value: object, *, fallback: str = "", max_length: int = MAX_NAME_LENGTH
) -> EmailName:
    """``value`` made safe to print in an email body or subject: one line,
    no markup, no link. ``fallback`` when nothing is left."""
    if isinstance(value, EmailName) and value and len(value) <= max_length:
        return value
    text = _SCHEME_URL.sub(" ", _folded_name(value))
    text = _WWW.sub(" ", text)
    return EmailName(_defanged_line(text, max_length) or fallback)


def _folded_name(value: object) -> str:
    """``value`` as the name filters read it: compatibility forms folded, no
    control or format characters, no brackets, every dot look-alike a dot."""
    text = unicodedata.normalize("NFKC", str(value or ""))
    # Brackets first: removed last, they would join what the filters read as two
    # words.
    return _MARKUP.sub("", _printable(text)).translate(_DOT_LOOKALIKES)


def name_has_link(value: object) -> bool:
    """Whether a name someone is about to give carries a web or email address,
    so a form can refuse it (decisions §882). The same reading as
    :func:`name_for_email`, with one difference: a dot between two words that
    are not in plain Latin letters counts only when a real top-level domain
    follows, because initials are written that way without a space
    (``И.И.Иванов``). The mail still brackets that dot."""
    text = _folded_name(value)
    if re.search(r"[@/\\]", text) or _WWW.search(text) or _ip_dots(text):
        return True
    for dot in re.finditer(r"\.", text):
        if not _dot_makes_a_domain(text, dot.start()):
            continue
        after = text[dot.end() : dot.end() + _TLD_WINDOW].casefold()
        if re.match(r"[a-z]{2}", after) or _starts_with_tld(after):
            return True
    return False


def reference_for_email(value: object, *, fallback: str = "") -> str:
    """An invoice or contract number for an email: exactly as typed, with only
    the dots and ``://`` of a link bracketed (decisions §882). People match on it,
    so unlike :func:`name_for_email` nothing in it is dropped, cut or folded to
    another character: ``INV-7 (www.acme.com)`` reads ``INV-7 (www[.]acme[.]com)``
    and ``№ 5`` stays ``№ 5``. Control and hidden characters, which cannot be
    shown, become spaces. Four numbers of 0 to 255 joined by dots print bracketed,
    since a mail client reads them as an address.

    Angle brackets stay too, so this is plain text and not an
    :class:`EmailName`: the caller escapes it for HTML, as the layout blocks do."""
    return _defanged_line(_printable(str(value or "")), MAX_REFERENCE_LENGTH) or fallback


def vendor_name_for_email(value: object, *, fallback: str = "") -> str:
    """A supplier's name for an email: every word stays, a web address in it only
    defanged, since a supplier is known by the whole of its name. Unlike a
    reference it loses its angle brackets, as every name does in mail."""
    text = _MARKUP.sub("", _printable(str(value or "")))
    return _defanged_line(text, MAX_VENDOR_NAME_LENGTH) or fallback


def product_name_for_email(value: object, *, fallback: str = "") -> str:
    """A white-label product name for an email (decisions §937): read as a
    supplier's name is, because a brand may be a domain. ``Acme.io`` reads
    ``Acme[.]io`` and ``www.acme.com`` is still named, not dropped."""
    return vendor_name_for_email(value, fallback=fallback)


# Full-width letters and digits, and the mathematical alphabets (`𝐞𝐯𝐢𝐥`).
_STYLED = re.compile(r"[\uff10-\uff19\uff21-\uff3a\uff41-\uff5a\U0001d400-\U0001d7ff]")


def free_text_for_email(value: object, *, max_length: int) -> str:
    """A sentence or two someone typed, quoted in mail the platform sends in
    their stead (the reason for an extension, decisions §874): one bounded
    line, no control or format characters, no markup brackets, and no link a
    mail client could make clickable.

    Unlike :func:`name_for_email` it drops no words: the reader is owed the
    text, so an address in it stays readable, only defanged
    (``https[://]pay[.]example``). It also leaves a dot look-alike alone where
    no domain follows, since that is the full stop of a Japanese or Chinese
    sentence. A caller still escapes it for HTML."""
    # Brackets first: removed last, they would join `evil.<com` into a domain.
    text = _MARKUP.sub("", _printable(str(value or "")))
    return _defanged_line(_unstyled(text), max_length)


def _unstyled(text: str) -> str:
    # Styled letters and digits read as the plain ones, and a link made of them
    # can work: folded one by one, so no other character changes.
    return _STYLED.sub(lambda m: unicodedata.normalize("NFKC", m.group(0)), text)


def lines_for_email(value: object) -> str:
    """A whole plain-text body someone wrote or a report built from what they
    typed: line breaks, spacing, brackets and length stay, and no link does
    (decisions §882). For ``body_text`` only: the layout escapes it for HTML."""

    def cell(text: str) -> str:
        return _defang(_unstyled(_printable(text)))

    # A tab is spacing too: it stays, and no link reaches across it.
    return "\n".join(
        "\t".join(cell(part) for part in line.split("\t")) for line in str(value or "").splitlines()
    )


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
