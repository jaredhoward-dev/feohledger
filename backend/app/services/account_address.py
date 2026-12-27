"""The one writer of an account's sign-in address (decisions §973).

``users.email`` is where an account's approve / reject links are mailed, and
``users.email_changed_at`` is what ends the ones already sent: a link minted at
or before it is refused (``api/email_actions._load_reviewer``, decisions §952).
The stamp is only worth something if every path that moves the address sets it.
The person's own change did; an administrator's and a directory's did not, so a
link in the old mailbox kept working until it expired.

An administrator's and a directory's route also hands a change to
``services/email_change.end_old_address``, which ends the password links and
the sign-in code in the old mailbox (decisions §1004).

So the address is assigned here and nowhere else. ``tests/
test_account_address_writer.py`` reads the source and fails on any other
assignment to an ``email`` attribute under ``app/`` that is not declared there
with its reason.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING

from app.utils.emails import normalize_email

if TYPE_CHECKING:
    from app.models.user import User


def set_account_email(account: User, address: str, *, at: datetime | None = None) -> bool:
    """Give ``account`` the address, and stamp the change when it is one.

    Returns whether the address changed. The comparison is the stored form's
    (trimmed, lower-cased): the same address resent, or resent in another
    case, is no change, ends no link and is not stamped. The caller owns the
    flush and the savepoint around it (``uq_users_email_lower`` decides), and
    a rollback of that savepoint takes the stamp back with the address.

    ``at`` is the caller's clock when it already holds one for the same
    transaction; the stamp is otherwise taken here.
    """
    new = normalize_email(address)
    if normalize_email(account.email) == new:
        if account.email != new:
            # A row stored before addresses were normalised: the same mailbox,
            # written in its stored form.
            account.email = new
        return False
    account.email = new
    account.email_changed_at = at or datetime.now(UTC)
    return True


def distrust_mailbox(account: User) -> None:
    """Stamp ``account`` as if its address had changed, leaving the address.

    For one case: a directory said a member it deactivates has another address
    and the change could not be made (decisions §1004). The mailbox is no
    longer known to be theirs, so approve / reject links already sent there
    stay refused if the membership comes back before the change does, and
    ``email_change.end_links_on_reactivation`` knows to end the rest.
    """
    account.email_changed_at = datetime.now(UTC)
