"""What a workspace may be called (decisions §809).

A workspace's name is typed by whoever created it and is then shown to
people outside it: suppliers in portal mail, an administrator's own staff in
every notice, someone looking up their sign-in page. The mail filter
(`services/email_text.name_for_email`) bounds how a name is printed; this
module bounds what can be stored, at every writer of ``organizations.name``:
self-service signup, the organization settings page, partner provisioning and
the ``create_tenant`` script (through ``tenant_provisioning.provision_tenant``).

A name is one line of visible text: no control characters (line breaks,
tabs), no format characters (direction overrides, zero-width joiners), no
line or paragraph separators, not blank, and at most
:data:`WORKSPACE_NAME_MAX_LENGTH` characters, the length the mail filter
prints whole. Names stored before this rule are not rewritten: they still
render through the filter, and sign-in never reads a name, so nothing breaks;
the next save of the settings page asks for a valid one.
"""

from __future__ import annotations

import unicodedata

from fastapi import HTTPException

from app.services.email_text import MAX_NAME_LENGTH

#: The longest name a workspace may have: the mail filter's own bound, so a
#: stored name is never cut with an ellipsis in a subject.
WORKSPACE_NAME_MAX_LENGTH = MAX_NAME_LENGTH

#: The coded refusal (`api/refusals.coded_refusal`) every writer answers.
WORKSPACE_NAME_INVALID = "workspace_name_invalid"

_INVALID_MESSAGE = (
    f"A workspace name must be one line of at most {WORKSPACE_NAME_MAX_LENGTH} "
    "characters, with no line breaks or hidden formatting characters."
)

_HIDDEN_CATEGORIES = frozenset({"Cc", "Cf", "Zl", "Zp", "Cs", "Co", "Cn"})


class WorkspaceNameError(ValueError):
    """A workspace name the rule refuses."""

    code = WORKSPACE_NAME_INVALID


def clean_workspace_name(value: str) -> str:
    """``value`` with surrounding whitespace trimmed, or
    :class:`WorkspaceNameError` if it breaks the rule."""
    name = (value or "").strip()
    if not name or len(name) > WORKSPACE_NAME_MAX_LENGTH:
        raise WorkspaceNameError(_INVALID_MESSAGE)
    if any(unicodedata.category(ch) in _HIDDEN_CATEGORIES for ch in name):
        raise WorkspaceNameError(_INVALID_MESSAGE)
    return name


def require_workspace_name(value: str, *, field: str = "name") -> str:
    """:func:`clean_workspace_name` at an HTTP boundary: a coded 422 the web
    client states in the reader's language."""
    from app.api.refusals import coded_refusal

    try:
        return clean_workspace_name(value)
    except WorkspaceNameError as exc:
        raise HTTPException(
            status_code=422,
            detail=coded_refusal(
                WORKSPACE_NAME_INVALID,
                str(exc),
                field=field,
                max_length=WORKSPACE_NAME_MAX_LENGTH,
            ),
        ) from exc
