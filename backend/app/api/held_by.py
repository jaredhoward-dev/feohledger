"""``?held_by=<user id>`` on a list: the open records of one kind that hold
that person's delete or erasure (``docs/decisions.md`` §819).

The "show these" link of a refused removal. The set comes from
``segregation_holds.open_record_ids``, the same pass that counted the kind in
the refusal, so the list is exactly the records counted. Answered only to
whoever may remove people (``user.manage``): who a record rests on is the
removal's question, not the list's. Only the acting workspace's database is
read, so an id from another workspace lists nothing.

The refusal counts the whole workspace, so a ``held_by`` view ignores the
selected entity (``X-Entity-ID``) the way the by-entity report does
(``docs/multi-entity.md``): every route that takes ``held_by`` passes its
entity through :func:`held_by_entity_scope`, and a sub-entity selected in the
switcher still lists every record counted, never that entity's share.
"""

import uuid

from fastapi import HTTPException

from app.api.deps import holds_any_permission
from app.api.permissions import PERM_USER_MANAGE
from app.api.refusals import role_not_permitted
from app.models.organization import Organization
from app.models.user import User


async def held_by_ids(
    held_by: uuid.UUID | None, kind: str, user: User, org: Organization
) -> set[uuid.UUID] | None:
    """The ``kind`` records holding ``held_by``, or ``None`` when the caller
    did not ask. 403 without ``user.manage``."""
    if held_by is None:
        return None
    if not holds_any_permission(user, (PERM_USER_MANAGE,)):
        raise HTTPException(status_code=403, detail=role_not_permitted())
    from app.services.segregation_holds import open_record_ids

    return await open_record_ids(org.db_name, held_by, kind)


def held_by_entity_scope(
    held_by: uuid.UUID | None, entity_id: uuid.UUID | None
) -> uuid.UUID | None:
    """The entity a list scopes to: ``None`` (every entity) when ``held_by``
    is asked, since the refusal it answers counted the whole workspace;
    otherwise the selected one."""
    return None if held_by is not None else entity_id
