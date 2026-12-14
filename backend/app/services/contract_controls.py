"""The gates for the contract lifecycle actions — activate / terminate / cancel /
renew, create a PO from a contract, and delete. Each is the ONE definition its
endpoint raises from and the row's ``actions`` verdict is read from (issue #575
§ One rule, one place; ``docs/decisions.md`` §507), so the /contracts list and
``ContractModal`` stop restating the status lists. The page's old copy had
already drifted: it hid Activate on an ``expired`` contract and Terminate on an
``expired`` one, both of which the endpoints accept, and hid Create PO on a
``draft`` the endpoint accepts.

Every gate returns an :class:`~app.api.refusals.ActionRefusal` or ``None``. The
endpoint raises ``refusal.http()``; every gate here is ``coded=True``, so the
409 ``detail`` is the coded ``{code, message, params}`` the verdict carries,
whose English ``message`` is the sentence the endpoint always answered with.
``api/contracts.contract_action_refusals`` ships ``refusal.verdict()`` on the
row after the endpoints' own role predicate.
"""

from __future__ import annotations

from typing import Literal

from fastapi import status

from app.api.refusals import ActionRefusal
from app.models.contract import Contract, ContractStatus

#: A lifecycle action (activate / terminate / cancel / renew / create_po) the
#: contract's current status does not allow. ``params``: ``status`` (the
#: contract's), ``action``. 409.
CONTRACT_STATUS_REFUSED = "contract_status_refused"
#: Delete of a contract that is neither ``draft`` nor ``cancelled``: an active
#: (or once-active) contract is part of the spend story, so it is terminated or
#: cancelled instead. ``params``: ``status``. 409.
CONTRACT_DELETE_REFUSED = "contract_delete_refused"

ContractTransition = Literal["activate", "terminate", "cancel"]

#: The statuses each one-step transition starts from. draft→active (sign),
#: expired→active (re-activate); active/expired→terminated; draft/active→
#: cancelled. Renew and create-PO have their own gates below.
TRANSITION_FROM: dict[str, frozenset[ContractStatus]] = {
    "activate": frozenset({ContractStatus.draft, ContractStatus.expired}),
    "terminate": frozenset({ContractStatus.active, ContractStatus.expired}),
    "cancel": frozenset({ContractStatus.draft, ContractStatus.active}),
}
#: Where each transition lands.
TRANSITION_TARGET: dict[str, ContractStatus] = {
    "activate": ContractStatus.active,
    "terminate": ContractStatus.terminated,
    "cancel": ContractStatus.cancelled,
}
#: Renew refuses only the two terminal statuses (it re-activates an expired
#: contract and pushes a draft's or active one's end date).
RENEW_REFUSED_FROM = frozenset({ContractStatus.terminated, ContractStatus.cancelled})
#: Only a draft or active contract spawns a PO.
CREATE_PO_FROM = frozenset({ContractStatus.draft, ContractStatus.active})
#: Only a draft or cancelled contract deletes.
DELETE_FROM = frozenset({ContractStatus.draft, ContractStatus.cancelled})


def _status_refusal(contract: Contract, action: str, message: str) -> ActionRefusal:
    return ActionRefusal(
        CONTRACT_STATUS_REFUSED,
        message,
        status.HTTP_409_CONFLICT,
        params={"status": str(contract.status), "action": action},
        coded=True,
    )


def contract_transition_refusal(
    contract: Contract, action: ContractTransition
) -> ActionRefusal | None:
    """Activate / terminate / cancel: the contract's status must be one the
    action starts from (:data:`TRANSITION_FROM`)."""
    if contract.status in TRANSITION_FROM[action]:
        return None
    return _status_refusal(
        contract, action, f"Cannot {action} a contract in '{contract.status}' status"
    )


def contract_renew_refusal(contract: Contract) -> ActionRefusal | None:
    """Renew: refused on a terminated or cancelled contract. (The new end date
    being after the current one is a check on the request body, a 400, and so
    not part of the row's verdict.)"""
    if contract.status not in RENEW_REFUSED_FROM:
        return None
    return _status_refusal(
        contract, "renew", f"Cannot renew a contract in '{contract.status}' status"
    )


def contract_create_po_refusal(contract: Contract) -> ActionRefusal | None:
    """Create PO: only a draft or active contract."""
    if contract.status in CREATE_PO_FROM:
        return None
    return _status_refusal(
        contract,
        "create_po",
        f"Cannot create a PO from a contract in '{contract.status}' status",
    )


def contract_delete_refusal(contract: Contract) -> ActionRefusal | None:
    """Delete: only a draft or cancelled contract."""
    if contract.status in DELETE_FROM:
        return None
    return ActionRefusal(
        CONTRACT_DELETE_REFUSED,
        f"Cannot delete a contract in '{contract.status}' status — terminate or cancel it instead",
        status.HTTP_409_CONFLICT,
        params={"status": str(contract.status)},
        coded=True,
    )


# --------------------------------------------------------------------------
# Figures on an ended contract (round 61)
# --------------------------------------------------------------------------

#: A ``PATCH`` that would change one of :data:`CONTRACT_LOCKED_FIGURE_FIELDS` on
#: a contract in :data:`FIGURES_LOCKED_STATUSES`. ``params``: ``status``,
#: ``fields`` (the locked fields the request would have changed). 409.
CONTRACT_FIGURES_LOCKED = "contract_figures_locked"

#: Terminated and cancelled are the ends no endpoint brings a contract back
#: from (renew refuses both), so what it committed is history: the spend and
#: compliance read against it must stay what it was. ``expired`` stays
#: editable — renew re-activates it, and its terms may be corrected first.
FIGURES_LOCKED_STATUSES = frozenset({ContractStatus.terminated, ContractStatus.cancelled})

#: The ``ContractUpdate`` fields that state what the contract committed —
#: money, its currency, the cap's switch, the lines a PO copies, the term the
#: compliance check dates invoices against, and the vendor it was struck with
#: (the compliance vendor check reads it). Every other PATCH field is in
#: :data:`CONTRACT_PATCH_FREE_FIELDS`; ``tests/test_contracts.py`` fails on a
#: ``ContractUpdate`` field in neither set.
CONTRACT_LOCKED_FIGURE_FIELDS = frozenset(
    {
        "currency",
        "total_value",
        "spend_limit",
        "not_to_exceed",
        "line_items",
        "start_date",
        "end_date",
        "signed_date",
        "vendor_id",
    }
)
#: The PATCH fields an ended contract still takes: what it is called and
#: described as, who owns it, and fields with no figure in them.
CONTRACT_PATCH_FREE_FIELDS = frozenset(
    {
        "contract_number",
        "title",
        "description",
        "contract_type",
        "auto_renew",
        "renewal_term_months",
        "renewal_notice_days",
        "payment_terms",
        "owner_user_id",
        "terms",
    }
)


def contract_figures_locked_refusal(
    contract: Contract, changed_fields: list[str] | set[str]
) -> ActionRefusal | None:
    """Refuse a PATCH that changes a locked figure of a terminated or cancelled
    contract. ``changed_fields`` is what the request would actually change, so
    a full-form save that resends the same figures is not refused."""
    if contract.status not in FIGURES_LOCKED_STATUSES:
        return None
    locked = sorted(set(changed_fields) & CONTRACT_LOCKED_FIGURE_FIELDS)
    if not locked:
        return None
    return ActionRefusal(
        CONTRACT_FIGURES_LOCKED,
        f"A {contract.status} contract's figures can't be changed ({', '.join(locked)})",
        status.HTTP_409_CONFLICT,
        params={"status": str(contract.status), "fields": locked},
        coded=True,
    )


def contract_edit_figures_refusal(contract: Contract) -> ActionRefusal | None:
    """The row's ``actions.edit_figures`` verdict: would a PATCH changing the
    contract's figures be accepted? The same gate the PATCH raises from, asked
    about every locked field, so the form disables those fields (with this
    reason) instead of letting them be edited and refusing on Save. The PATCH's
    own 409 names only the fields that request changed."""
    return contract_figures_locked_refusal(contract, CONTRACT_LOCKED_FIGURE_FIELDS)


# --------------------------------------------------------------------------
# Create PO: the not-to-exceed cap and duplicates (round 61)
# --------------------------------------------------------------------------

#: The PO would take the contract's live POs past its not-to-exceed limit.
#: ``params``: ``limit``, ``committed`` (live POs already drawn), ``requested``
#: (this PO), all exact decimal strings, and ``currency`` (the contract's). 409.
CONTRACT_PO_CAP_EXCEEDED = "contract_po_cap_exceeded"
#: The not-to-exceed limit cannot be measured in the contract's currency: the
#: contract records no valid currency, or a live PO drawn from it is in another
#: currency (or none). Never converted. ``params``: ``currency`` (the
#: contract's, or ``None``). 409.
CONTRACT_PO_CAP_UNMEASURABLE = "contract_po_cap_unmeasurable"
#: A PO with this number was already drawn from this contract (any status) —
#: the explicit-number double submit. ``params``: ``po_number``. 409.
CONTRACT_PO_NUMBER_TAKEN = "contract_po_number_taken"
#: The ``Idempotency-Key`` already made a PO from this contract, but this
#: request asks for a different one (another total, or another explicit number).
#: A replay returns the first PO only when it is the same request. ``params``:
#: ``po_number`` (the PO the key made). 409.
CONTRACT_PO_REQUEST_KEY_REUSED = "contract_po_request_key_reused"
#: ``line_item_ids`` names a line that is not this contract's, or names one
#: twice. ``params``: ``line_item_id`` (the first such id). 422.
CONTRACT_PO_LINE_UNKNOWN = "contract_po_line_unknown"
#: The lines ``line_item_ids`` names sum past the PO's ``total``: a PO's lines
#: never state more than the PO. ``params``: ``lines_total``, ``total`` (exact
#: decimal strings), ``currency`` (the contract's). 422.
CONTRACT_PO_LINES_EXCEED_TOTAL = "contract_po_lines_exceed_total"


def contract_po_line_unknown_refusal(line_item_id) -> ActionRefusal:
    return ActionRefusal(
        CONTRACT_PO_LINE_UNKNOWN,
        "A named line is not one of this contract's lines, or is named twice",
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        params={"line_item_id": str(line_item_id)},
        coded=True,
    )


def contract_po_lines_refusal(*, lines_total, total, currency: str | None) -> ActionRefusal | None:
    """The named lines may not state more than the PO they are on."""
    if lines_total <= total:
        return None
    label = f" {currency}" if currency else ""
    return ActionRefusal(
        CONTRACT_PO_LINES_EXCEED_TOTAL,
        f"The chosen lines ({lines_total}{label}) add up to more than the PO's total "
        f"({total}{label})",
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        params={"lines_total": str(lines_total), "total": str(total), "currency": currency},
        coded=True,
    )


def contract_po_cap(contract: Contract):
    """The ceiling a contract's POs may not pass, or ``None``.

    ``spend_limit``, binding only when ``not_to_exceed`` is set — the one pair
    ``contracts.md`` makes a hard limit, and exactly the cap the invoice-side
    compliance check measures (``contract_compliance``, decisions §472), so a PO
    and an invoice against the same contract meet the same rule. Without the
    flag an overage is advisory everywhere; ``total_value`` alone is a stated
    value, not a ceiling."""
    if not contract.not_to_exceed:
        return None
    return contract.spend_limit


def contract_po_cap_refusal(
    contract: Contract,
    *,
    currency: str | None,
    committed,
    committed_currencies: set[str | None],
    requested,
) -> ActionRefusal | None:
    """Would a PO of ``requested`` (in ``currency``, the contract's normalised
    code) take the contract's live POs (``committed``, summed in that currency;
    ``committed_currencies`` every currency they record) past its cap?"""
    cap = contract_po_cap(contract)
    if cap is None:
        return None
    if currency is None or committed_currencies - {currency}:
        return ActionRefusal(
            CONTRACT_PO_CAP_UNMEASURABLE,
            "This contract's not-to-exceed limit can't be measured: its purchase orders "
            "are not all in the contract's currency",
            status.HTTP_409_CONFLICT,
            params={"currency": currency},
            coded=True,
        )
    if committed + requested <= cap:
        return None
    return ActionRefusal(
        CONTRACT_PO_CAP_EXCEEDED,
        f"This PO ({requested} {currency}) would take the contract's purchase orders "
        f"({committed} {currency} already) past its not-to-exceed limit of {cap} {currency}",
        status.HTTP_409_CONFLICT,
        params={
            "limit": str(cap),
            "committed": str(committed),
            "requested": str(requested),
            "currency": currency,
        },
        coded=True,
    )


def contract_po_number_refusal(po_number: str) -> ActionRefusal:
    return ActionRefusal(
        CONTRACT_PO_NUMBER_TAKEN,
        f"A purchase order numbered {po_number} was already created from this contract",
        status.HTTP_409_CONFLICT,
        params={"po_number": po_number},
        coded=True,
    )


def contract_po_request_key_refusal(
    po, *, requested_total, requested_number: str | None, same_lines: bool = True
) -> ActionRefusal | None:
    """A replayed ``Idempotency-Key`` whose request differs from the PO it made.

    ``requested_total`` is the total this request states (a derived total is
    passed as the PO's own); ``requested_number`` the number it names, if
    any — an omitted number is the generated default, which a replay cannot
    restate, so it matches; ``same_lines`` whether it states the same line
    selection the first did (decisions §831)."""
    if same_lines and po.total == requested_total and requested_number in (None, po.po_number):
        return None
    return ActionRefusal(
        CONTRACT_PO_REQUEST_KEY_REUSED,
        f"This request's key already created purchase order {po.po_number} with different "
        "figures; open a new purchase order form to create another",
        status.HTTP_409_CONFLICT,
        params={"po_number": po.po_number},
        coded=True,
    )
