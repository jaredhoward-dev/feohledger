"""What a Slack or Teams button click answers, once the request is known to
come from the provider.

**A chat click never decides an invoice** (decisions §668). A button posted to
a channel is seen by everyone in it, and neither provider tells us, in a form
we can verify against a FeohLedger account, who clicked: Slack signs the
clicker's Slack user id, which maps to no user here without a linking step
this app does not have, and a Teams card action's body is the one we signed
when the card was posted, so the clicker is not in it at all. Acting on the
token alone would let whoever clicked decide as the reviewer the token names.
So approvals and rejections are made in the app, signed in, or from the
reviewer's own email links; new chat posts carry an "Open invoice" link and no
action buttons.

The interactivity routes stay, to answer the buttons on messages posted
before this change, and every answer is the same: nothing was recorded, open
the invoice in the app. The reply carries the invoice link only, never a
token: Slack shows it to the clicker alone, but a Teams reply lands in the
conversation for everyone.

* **An unverifiable token** (malformed, forged, wrong channel) or an unknown
  tenant gets ``None``: the route answers with its opaque ack, the same as a
  bad request signature. Nothing about the tenant or the invoice is said.
* **A genuinely signed token**, expired or not, gets the honest reply with the
  invoice link. Only a holder of a validly signed token gets it, and that
  token already names the tenant and invoice.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from app.api.email_actions import _resolve_org
from app.services.email_action_token import ActionToken
from app.utils.tenant_urls import invoice_url

logger = logging.getLogger(__name__)

OPEN_INVOICE_LABEL = "Open invoice"

#: The one answer to a signed chat click. A chat click acts only for the
#: person who clicked, and no chat click can be tied to a signed-in reviewer,
#: so none decides.
DECIDE_IN_APP_MESSAGE = (
    "Nothing was recorded. Invoices are approved or rejected in the app, "
    "signed in, so a decision is always made by the reviewer themselves. "
    "Open the invoice to review it."
)


@dataclass(frozen=True)
class ChatReply:
    """An honest answer to a signed click: the text, and the one link to show.

    ``link`` is the in-app invoice URL (sign-in required, no credential in
    it), or ``None`` when the tenant has no base URL configured; the route then
    sends the text alone."""

    text: str
    link: str | None = None
    link_label: str = OPEN_INVOICE_LABEL


async def chat_click_reply(
    ctrl_db: AsyncSession, decoded: ActionToken | None, *, channel: str
) -> ChatReply | None:
    """The answer to one chat button click whose request signature verified.

    ``decoded`` is the clicked token as the route verified it for its channel,
    with ``ignore_expiry`` (it only decides whether the reply is honest;
    nothing is ever decided here). ``None`` back means "answer opaquely": the
    token did not verify, or names an unknown tenant."""
    if decoded is None:
        logger.warning("%s interactivity: invalid action token", channel)
        return None
    org = await _resolve_org(ctrl_db, decoded.tenant_slug)
    if org is None:
        logger.warning("%s interactivity: unknown tenant", channel)
        return None
    logger.info("%s interactivity: click answered with the in-app link", channel)
    return ChatReply(DECIDE_IN_APP_MESSAGE, invoice_url(org.slug, org.settings, decoded.invoice_id))
